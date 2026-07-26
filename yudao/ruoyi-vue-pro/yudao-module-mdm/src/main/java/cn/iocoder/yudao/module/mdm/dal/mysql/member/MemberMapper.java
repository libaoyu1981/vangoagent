package cn.iocoder.yudao.module.mdm.dal.mysql.member;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.mybatis.core.mapper.BaseMapperX;
import cn.iocoder.yudao.framework.mybatis.core.query.LambdaQueryWrapperX;
import cn.iocoder.yudao.module.mdm.controller.admin.member.vo.MemberPageReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.member.MemberDO;
import org.apache.ibatis.annotations.Mapper;

@Mapper
public interface MemberMapper extends BaseMapperX<MemberDO> {

    default PageResult<MemberDO> selectPage(MemberPageReqVO reqVO) {
        return selectPage(reqVO, new LambdaQueryWrapperX<MemberDO>()
                .likeIfPresent(MemberDO::getCustomerId, reqVO.getCustomerId())
                .eqIfPresent(MemberDO::getMemberType, reqVO.getMemberType())
                .likeIfPresent(MemberDO::getSinopecCardNo, reqVO.getSinopecCardNo())
                .eqIfPresent(MemberDO::getStatus, reqVO.getStatus())
                .orderByDesc(MemberDO::getId));
    }

    default MemberDO selectByCustomerId(String customerId) {
        return selectOne(MemberDO::getCustomerId, customerId);
    }

}
