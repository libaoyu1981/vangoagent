package cn.iocoder.yudao.module.mdm.service.oilproduct;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.oilproduct.vo.OilProductImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.oilproduct.vo.OilProductImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.oilproduct.vo.OilProductPageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.oilproduct.vo.OilProductSaveReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.oilproduct.OilProductDO;

import jakarta.validation.Valid;
import java.util.List;

public interface OilProductService {

    Long createOilProduct(@Valid OilProductSaveReqVO createReqVO);

    void updateOilProduct(@Valid OilProductSaveReqVO updateReqVO);

    void deleteOilProduct(Long id);

    void deleteOilProductList(List<Long> ids);

    OilProductDO getOilProduct(Long id);

    PageResult<OilProductDO> getOilProductPage(OilProductPageReqVO pageReqVO);

    List<OilProductDO> getOilProductSimpleList();

    OilProductImportRespVO importOilProductList(List<OilProductImportExcelVO> importList, boolean updateSupport);

}
