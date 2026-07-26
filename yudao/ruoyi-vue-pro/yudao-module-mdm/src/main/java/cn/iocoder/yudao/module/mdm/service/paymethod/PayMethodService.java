package cn.iocoder.yudao.module.mdm.service.paymethod;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.paymethod.vo.PayMethodImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.paymethod.vo.PayMethodImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.paymethod.vo.PayMethodPageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.paymethod.vo.PayMethodSaveReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.paymethod.PayMethodDO;

import jakarta.validation.Valid;
import java.util.List;

public interface PayMethodService {

    Long createPayMethod(@Valid PayMethodSaveReqVO createReqVO);

    void updatePayMethod(@Valid PayMethodSaveReqVO updateReqVO);

    void deletePayMethod(Long id);

    void deletePayMethodList(List<Long> ids);

    PayMethodDO getPayMethod(Long id);

    PageResult<PayMethodDO> getPayMethodPage(PayMethodPageReqVO pageReqVO);

    List<PayMethodDO> getPayMethodSimpleList();

    PayMethodImportRespVO importPayMethodList(List<PayMethodImportExcelVO> importList, boolean updateSupport);

}
